package cn.iocoder.yudao.module.mdm.dal.mysql.shift;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.shift.vo.ShiftPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.shift.ShiftDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface ShiftMapper extends BaseMapperX<ShiftDO> {

    default PageResult<ShiftDO> selectPage(ShiftPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<ShiftDO>()
                .likeIfPresent(ShiftDO::getShiftCode, reqVO.getShiftCode())
                .likeIfPresent(ShiftDO::getShiftName, reqVO.getShiftName())
                .betweenIfPresent(ShiftDO::getBusinessDate, reqVO.getBusinessDate())
                .orderByDesc(ShiftDO::getId));
    }

    default ShiftDO selectByShiftCode(String shiftCode) {
        return selectOne(ShiftDO::getShiftCode, shiftCode);
    }

}
