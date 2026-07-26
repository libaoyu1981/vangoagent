package cn.iocoder.yudao.module.mdm.dal.mysql.paymethod;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.framework.mybatis.core.mapper.BaseMapperX;
import cn.iocoder.yudao.framework.mybatis.core.query.LambdaQueryWrapperX;
import cn.iocoder.yudao.module.mdm.controller.admin.paymethod.vo.PayMethodPageReqVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.paymethod.PayMethodDO;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface PayMethodMapper extends BaseMapperX<PayMethodDO> {

    default PageResult<PayMethodDO> selectPage(PayMethodPageReqVO reqVO) {
        return selectPage(reqVO, new LambdaQueryWrapperX<PayMethodDO>()
                .likeIfPresent(PayMethodDO::getPayCode, reqVO.getPayCode())
                .likeIfPresent(PayMethodDO::getPayName, reqVO.getPayName())
                .eqIfPresent(PayMethodDO::getCategoryLevel1, reqVO.getCategoryLevel1())
                .eqIfPresent(PayMethodDO::getStatus, reqVO.getStatus())
                .orderByDesc(PayMethodDO::getId));
    }

    default PayMethodDO selectByPayCode(String payCode) {
        return selectOne(PayMethodDO::getPayCode, payCode);
    }

}
