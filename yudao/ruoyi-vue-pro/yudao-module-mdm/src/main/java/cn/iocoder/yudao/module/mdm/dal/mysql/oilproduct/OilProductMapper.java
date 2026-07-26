package cn.iocoder.yudao.module.mdm.dal.mysql.oilproduct;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.oilproduct.vo.OilProductPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.oilproduct.OilProductDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface OilProductMapper extends BaseMapperX<OilProductDO> {

    default PageResult<OilProductDO> selectPage(OilProductPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<OilProductDO>()
                .likeIfPresent(OilProductDO::getOilCode, reqVO.getOilCode())
                .likeIfPresent(OilProductDO::getStandardName, reqVO.getStandardName())
                .eqIfPresent(OilProductDO::getCategory, reqVO.getCategory())
                .eqIfPresent(OilProductDO::getStatus, reqVO.getStatus())
                .orderByDesc(OilProductDO::getId));
    }

    default OilProductDO selectByOilCode(String oilCode) {
        return selectOne(OilProductDO::getOilCode, oilCode);
    }

}
